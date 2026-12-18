// NipptHybSeq.tsx — Hybridization & Sequencing (NIPT-style + Mix dilution table)
import { useState, useEffect, useCallback, useMemo, useRef } from "react";
import { ConfigProvider, Card, Table, Button, Tag, Modal, message, Typography, Input, InputNumber,
  Space, Popconfirm, Select, Checkbox, Form, DatePicker, TimePicker, Tooltip, Alert } from "antd";
import { PlusOutlined, ReloadOutlined, CheckOutlined, MenuFoldOutlined, MenuUnfoldOutlined, DeleteOutlined, DownloadOutlined } from "@ant-design/icons";
import { casesApi } from "../api";
import api from "../api/client";
import dayjs from "dayjs";
import { confirmBatchDelete } from "../utils/batchDelete";
const { Text, Title } = Typography;

const INDEX_LOOKUP: Record<string,{i7:string,i5:string}> = {
  "001":{i7:"CTGATCGT",i5:"GCGCATAT"},"002":{i7:"ACTCTCGA",i5:"CTGTACCA"},"003":{i7:"TGAGCTAG",i5:"GAACGGTT"},"004":{i7:"GAGACGAT",i5:"ACCGGTTA"},"005":{i7:"CTTGTCGA",i5:"CGATGTTC"},"006":{i7:"TTCCAAGG",i5:"CTACAAGG"},"007":{i7:"CGCATGAT",i5:"AAGCCTGA"},"008":{i7:"ACGGAACA",i5:"ACGAGAAC"},"009":{i7:"CGGCTAAT",i5:"CTCGTTCT"},"010":{i7:"ATCGATCG",i5:"TGGAAGCA"},
  "011":{i7:"GCAAGATC",i5:"AGTCGAAG"},"012":{i7:"GCTATCCT",i5:"AACAGGTG"},"013":{i7:"TACGCTAC",i5:"CGTGTGAT"},"014":{i7:"TGGACTCT",i5:"TCTTACGG"},"015":{i7:"AGAGTAGC",i5:"AAGGCGTA"},"016":{i7:"ATCCAGAG",i5:"TAACGTCG"},"017":{i7:"GACGATCT",i5:"TCGTGCAT"},"018":{i7:"AACTGAGC",i5:"CAATCAGG"},"019":{i7:"CTTAGGAC",i5:"ACTCCTAC"},"020":{i7:"GTGCCATA",i5:"CTCCTAGT"},
  "021":{i7:"GAATCCGA",i5:"AGCTAGTG"},"022":{i7:"TCGCTGTT",i5:"CAAGTCGT"},"023":{i7:"TTCGTTGG",i5:"TACACACG"},"024":{i7:"AAGCACTG",i5:"AGGTCAAC"},"025":{i7:"CCTTGATC",i5:"GATGGAGT"},"026":{i7:"GTCGAAGA",i5:"CCACATTG"},"027":{i7:"ACCACGAT",i5:"GTCTGCAA"},"028":{i7:"GATTACCG",i5:"TTGGACTG"},"029":{i7:"GCACAACT",i5:"CTGAACGT"},"030":{i7:"GCGTCATT",i5:"CAGACGTT"},
  "031":{i7:"ATCCGGTA",i5:"GACCGATA"},"032":{i7:"CGTTGCAA",i5:"ATAGAGCG"},"033":{i7:"GTGAAGTG",i5:"GAGCAATC"},"034":{i7:"CATGGCTA",i5:"CACACATC"},"035":{i7:"ATGCCTGT",i5:"AGATTGCG"},"036":{i7:"CAACACCT",i5:"AGCTACCA"},"037":{i7:"TGTGACTG",i5:"AGCCTATC"},"038":{i7:"GTCATCGA",i5:"GATCCACT"},"039":{i7:"AGCACTTC",i5:"ACGTCCAA"},"040":{i7:"GAAGGAAG",i5:"GACGTCAT"},
  "041":{i7:"GTTGTTCG",i5:"CCAACTTC"},"042":{i7:"CGGTTGTT",i5:"GTGGTATG"},"043":{i7:"ACTGAGGT",i5:"GTCAACAG"},"044":{i7:"TGAAGACG",i5:"ACATGCCA"},"045":{i7:"GTTACGCA",i5:"ATGGCGAT"},"046":{i7:"AGCGTGTT",i5:"CTTCGCAA"},"047":{i7:"GATCGAGT",i5:"GACGAACT"},"048":{i7:"ACAGCTCA",i5:"TACTGCTC"},"049":{i7:"GAGCAGTA",i5:"TGAGCTGT"},"050":{i7:"AGTTCGTC",i5:"ACTCGATC"},
  "051":{i7:"TTGCGAAG",i5:"AACACGCT"},"052":{i7:"ATCGCCAT",i5:"TGCGTAAC"},"053":{i7:"TGGCATGT",i5:"CGTCTTCA"},"054":{i7:"CTGTTGAC",i5:"ACCTCAGT"},"055":{i7:"CATACCAC",i5:"AACAACCG"},"056":{i7:"GAAGTTGG",i5:"CGAACAAC"},"057":{i7:"ATGACGTC",i5:"CTTCCTTC"},"058":{i7:"TTGGACGT",i5:"GAAGTGCT"},"059":{i7:"AGTGGATC",i5:"TCGATGAC"},"060":{i7:"GATAGGCT",i5:"CAGTCACA"},
  "061":{i7:"TGGTAGCT",i5:"AGGTGTTG"},"062":{i7:"CGCAATCT",i5:"ACAGGCAT"},"063":{i7:"GATGTGTG",i5:"TAGCCATG"},"064":{i7:"GATTGCTC",i5:"CACTTCAC"},"065":{i7:"CGCTCTAT",i5:"TTGCAACG"},"066":{i7:"TATCGGTC",i5:"TACCGGAT"},"067":{i7:"AACGTCTG",i5:"AATGACGC"},"068":{i7:"ACGTTCAG",i5:"AGTTGTGC"},"069":{i7:"CAGTCCAA",i5:"CGGTAATC"},"070":{i7:"TTGCAGAC",i5:"ATCGTGGT"},
  "071":{i7:"CAATGTGG",i5:"TCTTCGAC"},"072":{i7:"ACTCCATC",i5:"GATCAAGG"},"073":{i7:"GTTGACCT",i5:"CAGTGCTT"},"074":{i7:"CGTGTGTA",i5:"CCAACGAA"},"075":{i7:"ACGACTTG",i5:"AACAGCGA"},"076":{i7:"CACTAGCT",i5:"TCGGATTC"},"077":{i7:"ACTAGGAG",i5:"TATGGCAC"},"078":{i7:"GTAGGAGT",i5:"GTCCTAAG"},"079":{i7:"CCTGATTG",i5:"GCTCAGTT"},"080":{i7:"ATGCACGA",i5:"AGATCGTC"},
  "081":{i7:"CGACGTTA",i5:"CTCTGGAT"},"082":{i7:"TACGCCTT",i5:"GCTACTCT"},"083":{i7:"CCGTAAGA",i5:"AGAGTCCA"},"084":{i7:"ATCACACG",i5:"GTAGCGTA"},"085":{i7:"CACCTGTT",i5:"AGGATAGC"},"086":{i7:"CTTCGACT",i5:"GATCTTGC"},"087":{i7:"TGCTTCCA",i5:"CGATCGAT"},"088":{i7:"AGAACGAG",i5:"ATTAGCCG"},"089":{i7:"GTTCTCGT",i5:"TGTTCCGT"},"090":{i7:"TCAGGCTT",i5:"ATCATGCG"},
  "091":{i7:"CCTTGTAG",i5:"CCTTGGAA"},"092":{i7:"GAACATCG",i5:"TCGACAAG"},"093":{i7:"TAACCGGT",i5:"ATCGTCTC"},"094":{i7:"AACCGTTC",i5:"CTAGCTCA"},"095":{i7:"TGGTACAG",i5:"TCGAGAGT"},"096":{i7:"ATATGCGC",i5:"ACGATCAG"},"097":{i7:"GCCTATCA",i5:"AATGGTCG"},"098":{i7:"CTTGGATG",i5:"TCGCTATC"},"099":{i7:"AGTCTCAC",i5:"CGTCCATT"},"100":{i7:"CTCATCAG",i5:"TACTAGCG"},
  "101":{i7:"TGTACCGT",i5:"CCTAGAGA"},"102":{i7:"AAGTCGAG",i5:"CGCAATGT"},"103":{i7:"CACGTTGT",i5:"ACACCTCA"},"104":{i7:"TCACAGCA",i5:"GAGGCATT"},"105":{i7:"CTACTTGG",i5:"TACTCCAG"},"106":{i7:"CCTCAGTT",i5:"CAGCATAC"},"107":{i7:"TCCTACCT",i5:"ACTCTCCA"},"108":{i7:"ATGGCGAA",i5:"CTCTATCG"},"109":{i7:"CTTACCTG",i5:"GCAATGAG"},"110":{i7:"CTCGATAC",i5:"AAGCTGGT"},
  "111":{i7:"TCCGTGAA",i5:"CACGATTC"},"112":{i7:"TAGAGCTC",i5:"AGAAGCCT"},"113":{i7:"TGACTGAC",i5:"CAGAACTG"},"114":{i7:"TAGACGTG",i5:"CTCACCAA"},"115":{i7:"CCGGAATT",i5:"ACCGAATG"},"116":{i7:"CTCCTAGA",i5:"GCTTCACA"},"117":{i7:"CAACGGAT",i5:"GCCACTTA"},"118":{i7:"TGGCTATC",i5:"CATCACGT"},"119":{i7:"CGGTCATA",i5:"TGCTCTAC"},"120":{i7:"TCCAATCG",i5:"CAACTGAC"},
  "121":{i7:"GAGCTTGT",i5:"CCTCGAAT"},"122":{i7:"GAAGGTTC",i5:"CCAGTATC"},"123":{i7:"ATCTCGCT",i5:"AACAAGGC"},"124":{i7:"AGTTACGG",i5:"GAGACCAA"},"125":{i7:"GTGTCTGA",i5:"ATAGTCGG"},"126":{i7:"TGACTTCG",i5:"CTTAGGAC"},"127":{i7:"TGGATCAC",i5:"GCATTGGT"},"128":{i7:"ACACCAGT",i5:"AGTGCATC"},"129":{i7:"CAGGTTAG",i5:"AATCCAGC"},"130":{i7:"AGTTGGCT",i5:"GCAACCAT"},
  "131":{i7:"TCAACTGG",i5:"CGATTCTG"},"132":{i7:"CTGCACTT",i5:"AAGCGTTC"},"133":{i7:"ACACGGTT",i5:"TGGTTCGA"},"134":{i7:"AATACGCG",i5:"TGCGATAG"},"135":{i7:"TGCGAACT",i5:"CAACCGTA"},"136":{i7:"GCTGACTA",i5:"GACATCTC"},"137":{i7:"GTGGTGTT",i5:"GCTGTAAG"},"138":{i7:"GTGCTTAC",i5:"TTCCTCCT"},"139":{i7:"TCAAGGAC",i5:"CATTCGTC"},"140":{i7:"TGAACCTG",i5:"ACCTCTTC"},
  "141":{i7:"AGTGTTGG",i5:"CATTGACG"},"142":{i7:"GTACTCTC",i5:"TCCTGGTA"},"143":{i7:"CCGTATCT",i5:"TTCGTACG"},"144":{i7:"CGAAGAAC",i5:"CCTAAGTC"},"145":{i7:"AGCGGAAT",i5:"ACTGCACT"},"146":{i7:"GTGAGCTT",i5:"CGGATCAA"},"147":{i7:"CGTGATCA",i5:"GAATGGCA"},"148":{i7:"TCGCATTG",i5:"ACAGCAAG"},"149":{i7:"TGACGCAT",i5:"TCAGTAGG"},"150":{i7:"CCGATGTA",i5:"CAACTTGG"},
  "151":{i7:"TTCGCAGT",i5:"TCCGATCA"},"152":{i7:"ACGACAGA",i5:"CGCAACTA"},"153":{i7:"AGCTTGAG",i5:"GATCAGAC"},"154":{i7:"GAGTGGTT",i5:"GCATAACG"},"155":{i7:"GCTGTAAG",i5:"TACAGAGC"},"156":{i7:"CCAAGACT",i5:"CTCGGTAA"},"157":{i7:"ATTGCGTG",i5:"GTTATGGC"},"158":{i7:"CTGAAGCT",i5:"ACTCTGAG"},"159":{i7:"TAACGAGG",i5:"TAGTCTCG"},"160":{i7:"TCGTCTCA",i5:"AACGCACA"},
  "161":{i7:"TTCCTGTG",i5:"CTCCTGAA"},"162":{i7:"CGTTGAGT",i5:"GCATAGTC"},"163":{i7:"AGTCGCTT",i5:"TCGAACCT"},"164":{i7:"TAGGTAGG",i5:"CACAGACT"},"165":{i7:"CAGGAGAT",i5:"CCTTAGGT"},"166":{i7:"CATCGTGA",i5:"TACCTGCA"},"167":{i7:"TGTTGTGG",i5:"GTGTCCTT"},"168":{i7:"ACAGACCT",i5:"CTAGGTTG"},"169":{i7:"GTCCTTCT",i5:"TGTGTCAG"},"170":{i7:"TGATACGC",i5:"CAACGAGT"},
  "171":{i7:"CTGTGTTG",i5:"TAGGAGCT"},"172":{i7:"AACGTGGA",i5:"CCGATGTA"},"173":{i7:"GTTGCGAT",i5:"GACTTGTG"},"174":{i7:"AACGACGT",i5:"TCAATCCG"},"175":{i7:"CGTATTCG",i5:"TGTCGACT"},"176":{i7:"AGCAAGCA",i5:"AAGGAGAC"},"177":{i7:"TGTTCGAG",i5:"CGTATCTC"},"178":{i7:"CTCCATGT",i5:"ACACCGAT"},"179":{i7:"CGTCTTGT",i5:"TTGCGAGA"},"180":{i7:"ATAAGGCG",i5:"GCGTTAGA"},
  "181":{i7:"TGTCTGCT",i5:"GTCGATTG"},"182":{i7:"CGCTTAAC",i5:"AAGTCCTC"},"183":{i7:"GATCCATG",i5:"CAACTCCA"},"184":{i7:"ACCTCTGT",i5:"ATGCCTAG"},"185":{i7:"GCCACTTA",i5:"GAGTAGAG"},"186":{i7:"ACCTGACT",i5:"ACGCTTCT"},"187":{i7:"GTTAAGGC",i5:"ACCTTCGA"},"188":{i7:"ATGCCAAC",i5:"TTACCGAC"},"189":{i7:"AGAGGTTG",i5:"GTCATCGT"},"190":{i7:"ACCATCCA",i5:"CATACGGA"},
  "191":{i7:"GTGGATAG",i5:"TCACCTAG"},"192":{i7:"CTGAGATC",i5:"AGGCAATG"},"193":{i7:"CTTCGTTC",i5:"GAGAAGGT"},"194":{i7:"GTCTAGGT",i5:"ATCCACGA"},"195":{i7:"ACGTCGTA",i5:"CCATGAAC"},"196":{i7:"GAGCTCAA",i5:"GCATCCTA"},"197":{i7:"CGTGTACT",i5:"GTTCCATG"},"198":{i7:"CACTGACA",i5:"AGCTAAGC"},"199":{i7:"TCGTAGTC",i5:"CGAGTTAG"},"200":{i7:"GCACGTAA",i5:"CACATGGT"},
  "201":{i7:"CGCTGCTC",i5:"GATCTGCC"},"202":{i7:"ACATAGGC",i5:"CGCTGATA"},"203":{i7:"TGTGGTAC",i5:"CATCTGCT"},"204":{i7:"CACCACTA",i5:"TGACCGTT"},"205":{i7:"CTGCGTAT",i5:"ACAGTTCG"},"206":{i7:"ACGGTCTT",i5:"AACTCGGA"},"207":{i7:"GATTGGAG",i5:"CGAGAGAA"},"208":{i7:"TGTCCAGA",i5:"GCCAGAAT"},"209":{i7:"CCAGTGTT",i5:"CTAGCAGT"},"210":{i7:"TGCACCAA",i5:"CCGTTATG"},
  "211":{i7:"TTGACAGG",i5:"GAAGACTG"},"212":{i7:"AGGCATAG",i5:"AAGAGGCA"},"213":{i7:"TAGCCGAA",i5:"GACACAGT"},"214":{i7:"TTGTCGGT",i5:"GCCAATAC"},"215":{i7:"CATCTACG",i5:"AAGCATCG"},"216":{i7:"GCATACAG",i5:"TCAGCCTT"},"217":{i7:"ACAGCAAC",i5:"TCCTGACT"},"218":{i7:"CTGGTTCT",i5:"GATACCTG"},"219":{i7:"TCGACATC",i5:"ATCGGAGA"},"220":{i7:"AACCTCCT",i5:"AGGCTGAA"},
  "221":{i7:"CAGCGATT",i5:"CTCTCAGA"},"222":{i7:"AGGTCACT",i5:"CGACCTAA"},"223":{i7:"GCAATTCG",i5:"AACCAGAG"},"224":{i7:"GCTTCTTG",i5:"TAGAACGC"},"225":{i7:"AACTGGTG",i5:"GAACGTGA"},"226":{i7:"CGGAATAC",i5:"ACCATCCT"},"227":{i7:"GCTTCGAA",i5:"AGGAACAC"},"228":{i7:"CAAGGTCT",i5:"GATGCTAC"},"229":{i7:"AACCTTGG",i5:"CAGATCCT"},"230":{i7:"CCATACGT",i5:"CTCTTGTC"},
  "231":{i7:"TGGTCCTT",i5:"AGCCGTAA"},"232":{i7:"ACCGCATA",i5:"ACAACAGC"},"233":{i7:"CCTTCCTT",i5:"CTTCGGTT"},"234":{i7:"TACACGCT",i5:"AGAGCAGA"},"235":{i7:"TGCGTAGA",i5:"TAGCTGAG"},"236":{i7:"AAGAGCCA",i5:"TGGTGAAG"},"237":{i7:"ATGGAAGG",i5:"GTACGATC"},"238":{i7:"GCCAGTAT",i5:"CACTGTAG"},"239":{i7:"CGTAGGTT",i5:"TCACTCGA"},"240":{i7:"CGAGTATG",i5:"TGCACTTG"},
  "241":{i7:"CAAGTGCA",i5:"CATACTCG"},"242":{i7:"TCGAGTGA",i5:"AACCTACG"},"243":{i7:"CTACAGTG",i5:"ATACTGGC"},"244":{i7:"GATCGTAC",i5:"CCTTCCAT"},"245":{i7:"CTTCACCA",i5:"TGGCTCTT"},"246":{i7:"CTCAGCTA",i5:"TCTACGCA"},"247":{i7:"TCTGCTCT",i5:"AGCGTGTA"},"248":{i7:"AACCGAAG",i5:"AAGGAAGG"},"249":{i7:"GCTGTTGT",i5:"TATGCGGT"},"250":{i7:"TTACGGCT",i5:"AAGGACCA"},
  "251":{i7:"GACAAGAG",i5:"ACGTATGG"},"252":{i7:"AGGATCTG",i5:"CCAAGGTT"},"253":{i7:"GTAGCATC",i5:"AGACCTTG"},"254":{i7:"GTGTTCCT",i5:"TTCGAAGC"},"255":{i7:"AGGATGGT",i5:"GTATTCCG"},"256":{i7:"TCACGTTC",i5:"CACCAGTT"},"257":{i7:"GCGTTCTA",i5:"CAAGAAGC"},"258":{i7:"CTCTGGTT",i5:"CGAATTGC"},"259":{i7:"TTAGGTCG",i5:"AGTGACCT"},"260":{i7:"TCTGAGAG",i5:"AATCGCTG"},
  "261":{i7:"TTCAGCCT",i5:"AGGAGGTT"},"262":{i7:"TCTCCGAT",i5:"GATGTCGA"},"263":{i7:"CAGGTATC",i5:"AGAACCAG"},"264":{i7:"AGTCAGGA",i5:"GTTGCTGT"},"265":{i7:"AAGGCTGA",i5:"CTGTATGC"},"266":{i7:"CGATGCTT",i5:"CGTAGATG"},"267":{i7:"GTATTGGC",i5:"ACCGACAA"},"268":{i7:"ACTGTGTC",i5:"TTCGGCTA"},"269":{i7:"TGCCTCTT",i5:"CTATGCCT"},"270":{i7:"CAGTCTTC",i5:"CCTGTCAA"},
  "271":{i7:"CATAACGG",i5:"TTGGTGCA"},"272":{i7:"ACTGCTAG",i5:"AACACTGG"},"273":{i7:"ATTCTGGC",i5:"TCTGGACA"},"274":{i7:"TTCTCTCG",i5:"CTCCAATC"},"275":{i7:"TCCGAGTT",i5:"AAGACCGT"},"276":{i7:"CGAACTGT",i5:"ATACGCAG"},"277":{i7:"AACGGTCA",i5:"TAGTGGTG"},"278":{i7:"AGCAGATG",i5:"GTACCACA"},"279":{i7:"TATCAGCG",i5:"GCCTATGT"},"280":{i7:"TCAGACGA",i5:"ACTGCTTG"},
  "281":{i7:"ACCATGTG",i5:"TTACGTGC"},"282":{i7:"CTAACTCG",i5:"GACTACGA"},"283":{i7:"GCTTAGCT",i5:"TGTCAGTG"},"284":{i7:"CATGGAAC",i5:"AGTACACG"},"285":{i7:"TAGGATGC",i5:"TTGAGCTC"},"286":{i7:"GTTCATGG",i5:"TACGACGT"},"287":{i7:"TCGTGGAT",i5:"ACCTAGAC"},"288":{i7:"ACCTTCTC",i5:"GAACGAAG"},"289":{i7:"CATTGCCT",i5:"GATCTCAG"},"290":{i7:"CTAGGTGA",i5:"CTATCCAC"},
  "291":{i7:"TCCGTATG",i5:"TGGATGGT"},"292":{i7:"ACGATGAC",i5:"CAACCTCT"},"293":{i7:"GTCGGTAA",i5:"GTTGGCAT"},"294":{i7:"TCGAAGGT",i5:"GCCTTAAC"},"295":{i7:"AGAAGCGT",i5:"AGTCAGGT"},"296":{i7:"CTCTACTC",i5:"TAAGTGGC"},"297":{i7:"CTAGGCAT",i5:"ACAGAGGT"},"298":{i7:"TGGAGTTG",i5:"CATGGATC"},"299":{i7:"GAGGACTT",i5:"GTTAAGCG"},"300":{i7:"CAATCGAC",i5:"AGCAGACA"},
  "301":{i7:"TCTAACGC",i5:"CGCCTTAT"},"302":{i7:"TCTCGCAA",i5:"ACAAGACG"},"303":{i7:"ATCGGTGT",i5:"ACATGGAG"},"304":{i7:"GAGATACG",i5:"CTCGAACA"},"305":{i7:"GTCTCCTT",i5:"TGCTTGCT"},"306":{i7:"AGTCGACA",i5:"CGAATACG"},"307":{i7:"CGGATTGA",i5:"ACGTCGTT"},"308":{i7:"CACAAGTC",i5:"ATCGCAAC"},"309":{i7:"TACATCGG",i5:"TCCACGTT"},"310":{i7:"AGCTCCTA",i5:"CAACACAG"},
  "311":{i7:"ACTCGTTG",i5:"GCGTATCA"},"312":{i7:"CTGACACA",i5:"AGAAGGAC"},"313":{i7:"CAACCTAG",i5:"AGGTCTGT"},"314":{i7:"AAGGACAC",i5:"CCACAACA"},"315":{i7:"TGCAGGTA",i5:"TCACGATG"},"316":{i7:"ACCTAAGG",i5:"ATCTCCTG"},"317":{i7:"AGTCTGTG",i5:"CCTACCTA"},"318":{i7:"AGGTTCGA",i5:"AAGCGACT"},"319":{i7:"GACTATGC",i5:"ACTCAACG"},"320":{i7:"TTCAGGAG",i5:"CACAGGAA"},
  "321":{i7:"TGTGCGTT",i5:"TGAGACGA"},"322":{i7:"CGAGACTA",i5:"CCTCGTTA"},"323":{i7:"CTCAGAGT",i5:"AGCTTCAG"},"324":{i7:"GCCATAAC",i5:"CACGCAAT"},"325":{i7:"TTACCGAG",i5:"AGTCTTGG"},"326":{i7:"GCTCTGTA",i5:"CTTACAGC"},"327":{i7:"CGTTATGC",i5:"AACCACTC"},"328":{i7:"GTCTGATC",i5:"CTCAAGCT"},"329":{i7:"TAGTTGCG",i5:"TCTGTCGT"},"330":{i7:"TGATCGGA",i5:"ACTGCGAA"},
  "331":{i7:"CCAAGTTG",i5:"TACATCGG"},"332":{i7:"CCTACTGA",i5:"ATGCGTCA"},"333":{i7:"CTTGCTGT",i5:"CAATGCGA"},"334":{i7:"TGCCATTC",i5:"TGATCACG"},"335":{i7:"TTGATCCG",i5:"AAGCTCAC"},"336":{i7:"AGTGCAGT",i5:"ATTCCGCT"},"337":{i7:"GACTTAGG",i5:"GTTCTTCG"},"338":{i7:"CGTACGAA",i5:"AGATACGG"},"339":{i7:"TACCAGGA",i5:"GAGAGTAC"},"340":{i7:"CGTCAATG",i5:"CCAACACT"},
  "341":{i7:"GAAGAGGT",i5:"CAGGTTCA"},"342":{i7:"GACGAATG",i5:"GTCCTTGA"},"343":{i7:"AGGAGGAA",i5:"GTAAGCAC"},"344":{i7:"CTTACAGC",i5:"AACACCAC"},"345":{i7:"GAGATGTC",i5:"TAGTCAGC"},"346":{i7:"TACGGTTG",i5:"AGTTCGCA"},"347":{i7:"CTATCGCA",i5:"CGCGTATT"},"348":{i7:"TCGAACCA",i5:"AACCGTGT"},"349":{i7:"GAACGCTT",i5:"AAGTGCAG"},"350":{i7:"CAGAATCG",i5:"CCAGTTGA"},
  "351":{i7:"ATGGTTGC",i5:"AGCCAACT"},"352":{i7:"GCTGGATT",i5:"CTAACCTG"},"353":{i7:"GATGCACT",i5:"ACTGGTGT"},"354":{i7:"ACCAATGC",i5:"GTGATCCA"},"355":{i7:"GTCCTAAG",i5:"CGAAGTCA"},"356":{i7:"CCGACTAT",i5:"TCAGACAC"},"357":{i7:"TTGGTCTC",i5:"CCGTAACT"},"358":{i7:"GCCTTGTT",i5:"AGCGAGAT"},"359":{i7:"GATACTGG",i5:"GAACCTTC"},"360":{i7:"ATTCGAGG",i5:"ACAAGCTC"},
  "361":{i7:"GTCAGTTG",i5:"CGATTGGA"},"362":{i7:"GTAGAGCA",i5:"TATGACCG"},"363":{i7:"ACGTGATG",i5:"GATAGCCA"},"364":{i7:"TAAGTGGC",i5:"ATCCGTTG"},"365":{i7:"TGTGAAGC",i5:"TCTAGGAG"},"366":{i7:"CATTCGGT",i5:"AATTCCGG"},"367":{i7:"TTGGTGAG",i5:"CACGTCTA"},"368":{i7:"CAGTTCTG",i5:"GTCAGTCA"},"369":{i7:"AGGCTTCT",i5:"GAGCTCTA"},"370":{i7:"GAATCGTG",i5:"TTCACGGA"},
  "371":{i7:"ACCAGCTT",i5:"GTATCGAG"},"372":{i7:"CTCATTGC",i5:"CAGGTAAG"},"373":{i7:"CGATAGAG",i5:"TTCGCCAT"},"374":{i7:"TGGAGAGT",i5:"AGGTAGGA"},"375":{i7:"GTATGCTG",i5:"AACTGAGG"},"376":{i7:"CTGGAGTA",i5:"CCAAGTAG"},"377":{i7:"AATGCCTC",i5:"TGCTGTGA"},"378":{i7:"TGAGGTGT",i5:"ACAACGTG"},"379":{i7:"ACATTGCG",i5:"CTCGACTT"},"380":{i7:"TCTCTAGG",i5:"ACGGTACA"},
  "381":{i7:"CGCTAGTA",i5:"CTGATGAG"},"382":{i7:"AATGGACG",i5:"GTGAGACT"},"383":{i7:"GATAGCGA",i5:"CATCCAAG"},"384":{i7:"CGACCATT",i5:"TGATAGGC"}
};

/** 2026-11-09：测序平台改为设备编号（用户指定两项） */
const PLATFORM_OPTIONS = [
  { value: "YSFH-EI-035-01", label: "YSFH-EI-035-01（Illumian）" },
  { value: "YSFH-EI-035-02", label: "YSFH-EI-035-02（Salus）" },
];
/** 2026-11-09：杂交及测序设备（整批一套，不分男女；多个可多选）
 *  金属浴 YSFH-EI-010-02 / -07；PCR仪 YSFH-EI-024-05 / -12 / -07；Qubit YSFH-EI-021-02 */
type SeqDevItem = { key: "dev_metal" | "dev_pcr" | "dev_qubit"; label: string; options: string[]; multi?: boolean; width?: number };
const SEQ_DEVICES: SeqDevItem[] = [
  { key: "dev_metal", label: "金属浴", options: ["YSFH-EI-010-02", "YSFH-EI-010-07"], multi: true, width: 260 },
  { key: "dev_pcr", label: "PCR仪", options: ["YSFH-EI-024-05", "YSFH-EI-024-12", "YSFH-EI-024-07"], multi: true, width: 300 },
  { key: "dev_qubit", label: "Qubit定量仪", options: ["YSFH-EI-021-02"], multi: true, width: 200 },
];
/** 2026-11-09：杂交及测序 试剂目录（名称 + 货号，页面合并成一列显示）
 *  探针 / 封闭序列 / 定量试剂 是固定项；杂交试剂 2 选 1；测序试剂 6 选 1 */
type ReagentOpt = { value: string; label: string; cat: string };
const FIXED_REAGENTS = {
  probe: { label: "NIPPT探针", cat: "定制" },
  blocker: { label: "NadPrep NanoBlockers (for Illumina),96 rxn", cat: "1006102" },
  quant: { label: "VAHTS 1×dsDNA HS Assay Kit", cat: "EQ121-02" },
};
const HYB_REAGENTS: ReagentOpt[] = [
  { value: "1005421", label: "NadPrep Rapid Hybrid Capture Reagents v2,96 rxn", cat: "1005421" },
  { value: "1005101", label: "NadPrep Hybrid Capture Reagents, 96 rxn", cat: "1005101" },
];
const SEQ_REAGENTS: ReagentOpt[] = [
  { value: "PRM-PE150-150M", label: "Salus Pro测序试剂套装(PRM-PE150-150M)", cat: "PRM-PE150-150M" },
  { value: "PRM-PE100-250M", label: "Salus Pro测序试剂套装(PRM-PE100-250M)", cat: "PRM-PE100-250M" },
  { value: "PRM-PE75-500M", label: "Salus Pro测序试剂套装(PRM-PE75-500M)", cat: "PRM-PE75-500M" },
  { value: "PRM-SE50-500M", label: "Salus Pro测序试剂套装(PRM-SE50-500M)", cat: "PRM-SE50-500M" },
  { value: "20064346CN", label: "NextSeq 500/550 Mid Output Kit v2.5 (300 Cycles)", cat: "20064346 CN" },
  { value: "20064344CN", label: "NextSeq 500/550 High Output Kit v2.5 (300 Cycles)", cat: "20064344 CN" },
];
const RG_CATS: { key: "probe" | "blocker" | "hyb" | "seq" | "quant"; name: string }[] = [
  { key: "probe", name: "探针" },
  { key: "blocker", name: "封闭序列" },
  { key: "hyb", name: "杂交试剂" },
  { key: "seq", name: "测序试剂" },
  { key: "quant", name: "定量试剂" },
];
const rgOpts = (k: string): ReagentOpt[] => (k === "hyb" ? HYB_REAGENTS : k === "seq" ? SEQ_REAGENTS : []);

const READ_TYPE_OPTIONS = [{value:"PE75",label:"PE75"},{value:"PE100",label:"PE100"},{value:"PE150",label:"PE150"}];
const STEPS = [
  {key:"clean_equip",label:"设备准备"},{key:"reagent_prep",label:"试剂准备"},
  {key:"sample_prep",label:"样本准备"},{key:"on_machine",label:"上机测序"},{key:"cleanup",label:"清洁台面"},
];

interface MixItem { id:string; pooling_batch_id:string; pooling_batch_number:string; mix_name:string; female:number; male:number; data_amount:number;
  missing?: number;
  target_total?: number;
  pooling_failed_total?: number;
}
interface MixRow { mix_name:string; source:string; library_conc:number|null; input_amount:number; input_vol:number; expected_conc:number; water_added:number; }
interface SampleItem { id:string; patient_name:string; category:string; test_sample_id:string|null; }
interface BatchItem { id:string; batch_number:string; status:string; status_display:string; sample_count:number; female_count:number; male_blood_count:number; male_other_count:number; chip_number?:string; }
interface BatchDetail extends BatchItem { female_samples:SampleItem[]; male_blood_samples:SampleItem[]; male_other_samples:SampleItem[]; hyb_seq_data:any; }

export default function NipptHybSeq() {
  const [batches, setBatches] = useState<BatchItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [selectedBatch, setSelectedBatch] = useState<BatchDetail|null>(null);
  const [batchLoading, setBatchLoading] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [pendingMixes, setPendingMixes] = useState<MixItem[]>([]);
  const [selectedMixIds, setSelectedMixIds] = useState<Set<string>>(new Set());
  const [chipNumber, setChipNumber] = useState("");
  const [lastChipInfo, setLastChipInfo] = useState<{batch:string;chip:string}|null>(null);
  const [batchNumberPreview, setBatchNumberPreview] = useState("");
  const [saving, setSaving] = useState(false);
  const [form] = Form.useForm();

  // Sequencing state
  const [platform, setPlatform] = useState("");
  // 2026-11-09：芯片型号下拉已删除；杂交测序设备（整批一套，多选值「、」拼接）
  const [seqDev, setSeqDev] = useState<Record<string, string>>({});
  const [readType, setReadType] = useState("");
  const [seqKit, setSeqKit] = useState("");
  // 2026-11-09：试剂（整批一套）—— kit：杂交/测序/定量选择；rgLots：各类批号+有效期
  const [hybKit, setHybKit] = useState("");
  const [quantKitH, setQuantKitH] = useState("");
  const [rgLots, setRgLots] = useState<Record<string, { lot: string; expiry: string }>>({});
  const rgMemRef = useRef<any>({});              // 2026-12-18：试剂记忆 {probe:{lot,expiry},...,hyb:{kit:{...}},seq:{kit:{...}}}
  const rgMemPromiseRef = useRef<Promise<any>|null>(null);
  const [stepConfirmations, setStepConfirmations] = useState<Record<string,boolean>>({});
  const [mixRows, setMixRows] = useState<MixRow[]>([]);
  const [finalConc, setFinalConc] = useState(0.783);
/** 按 PT 编号排序（仅显示层）：与后端 Length(pt_number) 规则一致 —— 先按编号长度，再按序号。
 *  只复制数组、不动对象；用于 mix 表显示顺序，不参与 mix 分配。 */
/** 先女后男；男女内部按 PT 编号排序（兼容 ptId / test_sample_id 两种字段） */
const sortBySexThenPt = <T extends { ptId?: string; test_sample_id?: string; category?: string }>(arr: T[]): T[] => {
  const pt = (o: any) => String(o?.ptId || o?.test_sample_id || "");
  const k = (s: string) => s.replace(/^PT/i, "");
  return [...arr].sort((a, b) => {
    const fa = a.category === "FEMALE_BLOOD" ? 0 : 1;
    const fb = b.category === "FEMALE_BLOOD" ? 0 : 1;
    if (fa !== fb) return fa - fb;
    const ka = k(pt(a)), kb = k(pt(b));
    if (ka.length !== kb.length) return ka.length - kb.length;
    return ka.localeCompare(kb, "en", { numeric: true });
  });
};

const PERSONS = ["吴书凌","叶丽婷","何家宇","胡煜敏","付慧珠","杜兴琼","龙雨青","张斯栋","郭爽洁","林琦","林洋鸿","杨思婷","李彩娟"];

/** 操作人/审核人：多选（数组）↔ 存储文本（顿号分隔；兼容历史单值） */
const joinPersons = (v?: string[] | string | null): string =>
  Array.isArray(v) ? v.filter(Boolean).join("、") : (v || "");
const splitPersons = (v?: string | string[] | null): string[] =>
  Array.isArray(v) ? v.filter(Boolean)
    : (v || "").split("、").map((x: string) => x.trim()).filter(Boolean);

const [operators, setOperators] = useState<Record<string,string[]>>({});
const [reviewers, setReviewers] = useState<Record<string,string[]>>({});

  const fetchBatches = useCallback(async()=>{setLoading(true);try{const r=await(casesApi as any).listHybSeqBatches();setBatches(r.data?.results||[])}catch{}finally{setLoading(false)}},[]);
  useEffect(()=>{fetchBatches()},[fetchBatches]);

  // 从服务器数据构建 mix rows（加载 / 完成前对比共用，防构建产物误报）
  const buildMixRowsFromServer = (sd:any, d:any): any[] => {
    let rows = sd.mix_rows || [];
    if (rows.length === 0 && sd.mix_ids && sd.mix_ids.length > 0) {
      const mixSrc = d.mix_sources || sd.mix_sources || [];
      const chip = sd.chip_number || "";
      rows = sd.mix_ids.map((_:string, i:number) => ({
        mix_name: chip ? `${chip}Mix${i+1}` : `mix${i+1}`,
        source: mixSrc[i] || "", library_conc: null, input_amount: 10, input_vol: 0, expected_conc: 0.8, water_added: 0,
      }));
    }
    return rows;
  };

  // 2026-12-18：试剂记忆（按 类别+试剂盒 的 批号/有效期）—— 进页面 / 保存后 / 新建批次后都要刷新
  const loadReagentMem = useCallback(async () => {
    try {
      const r = await (casesApi as any).hybSeqReagentDefaults?.();
      rgMemRef.current = (r && r.data && r.data.slots) || {};
    } catch { /* 读不到就按空处理 */ }
    return rgMemRef.current;
  }, []);
  /** fetchDetail 开头 await：杜绝「进页面马上点批次」时记忆还没回来 → 带不出值 */
  const ensureReagentMem = useCallback(async () => {
    if (!rgMemPromiseRef.current) rgMemPromiseRef.current = loadReagentMem();
    return rgMemPromiseRef.current;
  }, [loadReagentMem]);
  const refreshReagentMem = useCallback(async () => {
    rgMemPromiseRef.current = loadReagentMem();
    return rgMemPromiseRef.current;
  }, [loadReagentMem]);
  useEffect(() => { ensureReagentMem(); }, [ensureReagentMem]);

  const fetchDetail = async(id:string)=>{
    setBatchLoading(true);
    try{
      const r=await(casesApi as any).getHybSeqBatch(id);
      const d=r.data; setSelectedBatch(d);
      const sd=d.hyb_seq_data||{};
      setPlatform(sd.platform||""); setReadType(sd.read_type||""); setStepConfirmations(sd.step_confirmations||{});
      // 2026-12-18：试剂 —— 本批次已存（含建批次种子）只用本批次的值（空也照原样）；
      //   从未存过试剂（升级前的老草稿）→ 固定类带记忆、杂交/测序先空（选盒后由 onKitChange 带出该盒槽位）
      await ensureReagentMem();
      { const mem = rgMemRef.current || {};
        const hasSavedReagents = RG_CATS.some(c => (`reagent_${c.key}_lot` in sd));
        const kitOf = (k: string) => k === "hyb" ? (sd.hyb_kit || "") : k === "seq" ? (sd.sequencing_kit || "") : "";
        const memSlot = (k: string) => {
          const kit = kitOf(k);
          if (k === "hyb" || k === "seq") return kit ? ((mem[k] || {})[kit] || null) : null;
          return mem[k] || null;
        };
        setHybKit(sd.hyb_kit || ""); setSeqKit(sd.sequencing_kit || ""); setQuantKitH(sd.quant_kit || "");
        const lots: any = {};
        RG_CATS.forEach(c => {
          if (hasSavedReagents) {
            lots[c.key] = { lot: sd[`reagent_${c.key}_lot`] || "", expiry: sd[`reagent_${c.key}_expiry`] || "" };
          } else {
            const slot = memSlot(c.key);
            lots[c.key] = { lot: slot?.lot || "", expiry: slot?.expiry || "" };
          }
        });
        setRgLots(lots); }
      // 设备：本批次已存 > 唯一型号默认
      setSeqDev(Object.fromEntries(SEQ_DEVICES.map(d => [d.key, sd[d.key] || (d.options.length === 1 ? d.options[0] : "")])));
      setMixRows(buildMixRowsFromServer(sd, d)); setFinalConc(sd.final_conc??0.783);
      form.setFieldsValue({
        seq_date:sd.seq_date?dayjs(sd.seq_date):dayjs(), seq_time:sd.seq_time?dayjs(sd.seq_time):dayjs(),
        read_type:sd.read_type||"",
        chip_number:sd.chip_number||"",
      });
    }catch{message.error("加载失败")}finally{setBatchLoading(false)}
  };

  /** 2026-12-18：换试剂盒 → 带出该盒上次的 批号/有效期（没记录则清空，绝不把旧盒的批号留在新盒上）；
   *  若换回本批次保存时的那个盒，用本批次自己的值。 */
  const kitSlotFor = (cat: "hyb" | "seq", kit: string) => {
    const sd = (selectedBatch as any)?.hyb_seq_data || {};
    const savedKit = (cat === "hyb" ? sd.hyb_kit : sd.sequencing_kit) || "";
    if (kit && kit === savedKit && (`reagent_${cat}_lot` in sd)) {
      return { lot: sd[`reagent_${cat}_lot`] || "", expiry: sd[`reagent_${cat}_expiry`] || "" };
    }
    return (kit && (((rgMemRef.current || {})[cat] || {})[kit])) || { lot: "", expiry: "" };
  };
  const onKitChange = (cat: "hyb" | "seq", v: any) => {
    const kit = v || "";
    if (cat === "hyb") setHybKit(kit); else setSeqKit(kit);
    const slot = kitSlotFor(cat, kit);
    setRgLots(p => ({ ...p, [cat]: { lot: slot.lot || "", expiry: slot.expiry || "" } }));
  };

  const openNewBatch = async()=>{
    try{
      const r=await(casesApi as any).pendingHybSeqMixes();
      setPendingMixes(r.data?.mixes||[]); setSelectedMixIds(new Set()); setChipNumber("");
      const lastWithChip = (batches||[]).find(b=>(b as any).chip_number);
      setLastChipInfo(lastWithChip?{batch:lastWithChip.batch_number,chip:(lastWithChip as any).chip_number}:null);
      const now=new Date();
      setBatchNumberPreview(`${now.getFullYear()}${String(now.getMonth()+1).padStart(2,"0")}${String(now.getDate()).padStart(2,"0")}-SEQ-???`);
      setModalOpen(true);
    }catch{message.error("加载失败")}
  };

  /** 2026-11-20：创建中锁（防连点建出重复批次） */
  const [creating, setCreating] = useState(false);
  const createBatch = async()=>{
    if(creating) return;
    if(selectedMixIds.size===0){message.warning("请选择mix");return}
    setCreating(true);
    try{
      const mixIds = Array.from(selectedMixIds);
      const sources = mixIds.map(mid=>{
        const pm = pendingMixes.find((m:MixItem)=>m.id===mid);
        return pm?.mix_name || "";
      });
      const r=await(casesApi as any).createHybSeqBatch({mix_ids:mixIds, mix_sources:sources, chip_number:chipNumber});
      if(r.data?.idempotent) message.info(`批次 ${r.data.batch_number} 已存在，未重复创建`);
      else message.success(`批次 ${r.data.batch_number} 已创建`);
      setModalOpen(false); refreshReagentMem(); fetchBatches();
    }catch(e:any){message.error(e?.response?.data?.detail||"创建失败")}
    finally{setCreating(false)}
  };

  // Mix table computations
  const mixSums = useMemo(()=>{
    const totalInput = mixRows.reduce((s,r)=>s+(r.input_amount??0),0);
    const totalVol = mixRows.reduce((s,r)=>s+(r.input_vol??0),0);
    const theoryConc = totalVol>0?totalInput/totalVol:0;
    // 2026-10-16 口径变更：加水量按「预期浓度」倒推（全表统一，取第一行的预期浓度）。
    // 「最终检测浓度」仅保留记录/备查，不再参与计算。
    const expectedConc = Number((mixRows[0] as any)?.expected_conc ?? 0.8) || 0;
    const water = (expectedConc>0 && totalVol>0) ? (theoryConc/expectedConc-1)*totalVol : 0;
    return {totalInput, totalVol, theoryConc:Math.round(theoryConc*100)/100,
            expectedConc, water:Math.round(water*100)/100};
  },[mixRows]);

  /** 标准行数 = 创建批次时选的 mix 个数；下标 >= 它的行是「新增行」(研发样本) */
  const baseMixCount = (((selectedBatch as any)?.hyb_seq_data || {}).mix_ids || []).length;
  const isExtraRow = (i:number) => baseMixCount > 0 && i >= baseMixCount;

  /** Mix 稀释表：回车后聚焦「下一行·同一列」的输入框（表末行不动）。
   *  id 约定：mix-<列>-<行号>，列：conc=文库浓度 / amount=投入量 / expect=预期浓度 */
  const focusMixCell = (col:"conc"|"amount"|"expect", i:number)=>{
    const el = document.getElementById(`mix-${col}-${i}`) as HTMLInputElement | null;
    if (!el) return;
    el.focus();
    // select 放到下一帧，避免 antd InputNumber 内部的 focus 处理把选区重置
    requestAnimationFrame(()=>{ try { el.select(); } catch {} });
  };

  const updateMixCell = (i:number, field:string, val:any)=>{
    setMixRows(prev=>{
      const next=[...prev]; const r={...next[i]};
      (r as any)[field]=val;
      if(field==="library_conc") r.input_vol=(r.input_amount??0)/(val||1);
      if(field==="input_amount") r.input_vol=val/(r.library_conc||1);
      next[i]=r; return next;
    });
  };

  /** 保存前校验：返回缺失项列表（操作人+审核人） */
  const validateBeforeSave = (): string[] => {
    const missing: string[] = [];
    if (!selectedBatch) return missing;
    if (!(operators[selectedBatch.id] || []).length && !(selectedBatch as any).operator_name) missing.push("选择操作人");
    if (!(reviewers[selectedBatch.id] || []).length && !(selectedBatch as any).reviewer) missing.push("选择审核人");
    return missing;
  };

  /** 保存操作人/审核人（主保存同步调用；独立保存按钮复用；走 axios 自动刷新 token） */
  const savePersons = async (): Promise<boolean> => {
    if (!selectedBatch) return false;
    try {
      await api.patch("/cases/hybseq/" + selectedBatch.id + "/", {
        operator_name: joinPersons(operators[selectedBatch.id]) || (selectedBatch as any).operator_name || "",
        reviewer: joinPersons(reviewers[selectedBatch.id]) || (selectedBatch as any).reviewer || "",
      });
      return true;
    } catch { return false; }
  };

  // 深度规范化（键排序 / 去 undefined）——JSONB 读回时键序会变，对比需先规范化
  const canon = (o:any):any => {
    if (o === undefined || o === null) return undefined;
    if (Array.isArray(o)) { const r = o.map(canon); return r.length === 0 ? undefined : r; }
    if (typeof o === "object") {
      if (typeof o.toJSON === "function") { try { return canon(o.toJSON()); } catch { return undefined; } }
      const acc:any = {};
      Object.keys(o).sort().forEach(k => {
        const v = o[k];
        if (v === undefined || v === null || v === "") return;
        const cv = canon(v);
        if (cv !== undefined) acc[k] = cv;
      });
      return Object.keys(acc).length === 0 ? undefined : acc;
    }
    return o === "" ? undefined : o;
  };

  /** 汇总样本（先女后男、男女内部按 PT）；已完成批次保持原顺序 */
  const hybRows = useMemo(() => {
    const raw = [...(selectedBatch?.female_samples||[]),...(selectedBatch?.male_blood_samples||[]),...(selectedBatch?.male_other_samples||[])];
    if (!selectedBatch) return raw;
    return selectedBatch.status === "COMPLETED" ? raw : sortBySexThenPt(raw as any[]);
  }, [selectedBatch]);

  /** Index 查重（本批次全部行；2026-10-14 用户口径：只提醒不拦，允许保存与完成）
   *  归一化口径与页面自己查 INDEX_LOOKUP 的尺子一致：数字→补足 3 位（7 与 007 同号，i7/i5 相同）；
   *  非数字→原文大写。
   *  ⚠️ 空 index 不参与重复比较：展示层 `s.index || String(i+1)` 会退化成行号，会和真实 index 假撞车；
   *     空值单独统计提示（会生成错误上传ID）。
   *  ⚠️ 一个杂交批次会混多个上游 mix，所以必须覆盖本批次全部行，不能只比单个上游。 */
  const hybIndexCheck = useMemo(() => {
    const occ = new Map<string, {pt:string; no:number}[]>();
    let empty = 0;
    hybRows.forEach((s0:any, i:number) => {
      const raw = (s0?.index ?? "").toString().trim();
      if (!raw) { empty++; return; }
      const key = /^\d+$/.test(raw) ? String(parseInt(raw, 10)).padStart(3, "0") : raw.toUpperCase();
      const list = occ.get(key) || [];
      list.push({ pt: s0?.test_sample_id || "-", no: i + 1 });
      occ.set(key, list);
    });
    const dups = new Map<string, {pt:string; no:number}[]>();
    occ.forEach((v, k) => { if (v.length > 1) dups.set(k, v); });
    return { dups, empty, total: hybRows.length };
  }, [hybRows]);

  // ── Index 列表 CSV 下载（SampleSheet 格式，参考 NIPT 上机测序）──
  const handleDownloadCsv = () => {
    if (!selectedBatch) return;
    const all = hybRows;
    const chip = selectedBatch.hyb_seq_data?.chip_number || selectedBatch.batch_number;
    const header = "Sample_ID,Index1_i7,Index2_i5,Mismatch";
    const rows = all.map((s:any, i:number) => {
      const idxVal = s.index||String(i+1);
      const idxNum = parseInt(idxVal)||0;
      const padded = String(idxNum||"").padStart(3,"0");
      const seq = INDEX_LOOKUP[padded] || {i7:"",i5:""};
      // 2026-11-18：与页面「上传ID」列同一口径（chip 前缀）
      const uploadId = "chip"+chip+"_"+padded+"_"+(s.test_sample_id||"-");
      return uploadId+","+seq.i7+","+seq.i5+",";
    });
    const csv = "\uFEFF" + header + "\n" + rows.join("\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "SampleSheet_" + selectedBatch.batch_number + ".csv";
    a.click();
    URL.revokeObjectURL(url);
  };

  // 构建与保存一致的 hyb_seq_data（保存 / 完成前未保存检测共用）
  const buildSd = ():any => ({
    platform, read_type:readType, sequencing_kit:seqKit, step_confirmations:stepConfirmations,
    // 2026-11-09：试剂（整批一套，名称固定/单选 + 批号有效期）
    hyb_kit: hybKit, quant_kit: quantKitH,
    ...Object.fromEntries(Object.entries(rgLots).flatMap(([k, v]: any) => [
      [`reagent_${k}_lot`, v?.lot || ""], [`reagent_${k}_expiry`, v?.expiry || ""],
    ])),
    // 2026-11-09：杂交及测序设备（整批一套）
    ...Object.fromEntries(SEQ_DEVICES.map(d => [d.key, seqDev[d.key] || ""])),
    ...form.getFieldsValue(), mix_rows:mixRows, final_conc:finalConc,
  });

  const save = async()=>{
    if(!selectedBatch)return;
    // 保存前校验：操作人 + 审核人
    const missing = validateBeforeSave();
    if (missing.length) { message.warning(`保存前请先：${missing.join("、")}`); return; }
    // Index 查重：只提醒不拦（用户 2026-10-14 选定），照常保存
    if (hybIndexCheck.dups.size || hybIndexCheck.empty) {
      const _brief = Array.from(hybIndexCheck.dups.keys()).slice(0, 8).join("、");
      message.warning({ duration: 6, content:
        `保存前注意：${hybIndexCheck.dups.size ? `有 ${hybIndexCheck.dups.size} 个重复 Index（${_brief}${hybIndexCheck.dups.size > 8 ? "…" : ""}）` : "Index 无重复"}`
        + `${hybIndexCheck.empty ? `；另有 ${hybIndexCheck.empty} 个样本未填 Index` : ""}（不影响保存）` });
    }
    // 一并保存操作人/审核人
    if (!(await savePersons())) { message.error("操作人/审核人保存失败"); return; } setSaving(true);
    try{
      const sd = buildSd();
      await(casesApi as any).saveHybSeq(selectedBatch.id,{hyb_seq_data:sd});
      await refreshReagentMem();     // 2026-12-18：保存后刷新试剂记忆 → 同一会话新建批次立即用新值
      message.success("保存成功"); fetchDetail(selectedBatch.id); fetchBatches();
    }catch{message.error("保存失败")}finally{setSaving(false)}
  };

  /** 未保存改动检测（完成 / 切换批次共用）：与服务器最新数据深度对比 */
  const checkUnsaved = async (): Promise<boolean> => {
    if (!selectedBatch) return false;
    try {
      const fr = await (casesApi as any).getHybSeqBatch(selectedBatch.id);
      const fresh = fr.data;
      const curOp = joinPersons(operators[selectedBatch.id]) || (selectedBatch as any).operator_name || "";
      const curRv = joinPersons(reviewers[selectedBatch.id]) || (selectedBatch as any).reviewer || "";
      // 与加载路径对齐（构建产物 / 系统默认值不算未保存修改）
      const sdCur = buildSd();
      const sdFresh = JSON.parse(JSON.stringify(fresh.hyb_seq_data || {}));
      sdFresh.mix_rows = buildMixRowsFromServer(sdFresh, fresh);
      if (sdFresh.final_conc == null) sdFresh.final_conc = 0.783;
      // 旧格式键（保存后被 mix_rows 取代 / 后端维护），对比时忽略
      delete (sdFresh as any).mix_ids; delete (sdFresh as any).mix_sources;
      delete (sdFresh as any).pooling_batch_id; delete (sdFresh as any).pooling_batch_ids;
      if (sdFresh.seq_date == null) delete (sdCur as any).seq_date;
      if (sdFresh.seq_time == null) delete (sdCur as any).seq_time;
      // 2026-11-12：只比较「前端负责的键」。
      // hyb_seq_data 里还有建批次时后端写入的派生键（chip / mix_ids / mix_sources /
      // pooling_batch_* 等），前端保存时不会重建它们，全量对比会永远判定「有未保存」
      // —— 用户报障 batch 20261112-01-001：点了保存再点完成仍提示未保存。
      const _curObj: any = canon(sdCur) || {};
      const _freObj: any = canon(sdFresh) || {};
      const _freCmp: any = {};
      Object.keys(_curObj).forEach((k) => { if (_freObj[k] !== undefined) _freCmp[k] = _freObj[k]; });
      return JSON.stringify(_curObj) !== JSON.stringify(_freCmp)
        || curOp !== (fresh.operator_name || "") || curRv !== (fresh.reviewer || "");
    } catch { return false; /* 拉取失败不阻塞 */ }
  };

  /** 切换批次（含未保存改动确认，防静默丢失编辑） */
  const switchBatch = async (id: string) => {
    if (id === selectedBatch?.id) return;
    if (batchLoading) return; /* 加载中忽略点击，防竞态 */

    if (selectedBatch && await checkUnsaved()) {
      Modal.confirm({
        title: "有未保存的修改",
        content: "当前批次有未保存的修改，切换后将丢失。是否继续切换？",
        okText: "继续切换", cancelText: "取消", okButtonProps: { danger: true },
        onOk: () => { fetchDetail(id); },
      });
      return;
    }
    fetchDetail(id);
  };

  const completeBatch = async()=>{
    if(!selectedBatch)return;
    // 完成前校验：操作人+审核人 + 平台/日期/试剂/Chip号
    const miss = validateBeforeSave();
    const fv = form.getFieldsValue();
    if (!platform) miss.push("选择测序平台");
    if (!fv.seq_date) miss.push("选择日期");
    if (!seqKit) miss.push("选择测序试剂");
    if (!fv.chip_number) miss.push("填写Chip号");
    if (miss.length) { message.warning(`完成前请先：${miss.join("、")}`); return; }
    // Index 查重：只提醒不拦（用户 2026-10-14 选定）
    if (hybIndexCheck.dups.size || hybIndexCheck.empty) {
      const _brief2 = Array.from(hybIndexCheck.dups.keys()).slice(0, 8).join("、");
      message.warning({ duration: 6, content:
        `完成前注意：${hybIndexCheck.dups.size ? `有 ${hybIndexCheck.dups.size} 个重复 Index（${_brief2}${hybIndexCheck.dups.size > 8 ? "…" : ""}）` : "Index 无重复"}`
        + `${hybIndexCheck.empty ? `；另有 ${hybIndexCheck.empty} 个样本未填 Index` : ""}（不影响完成）` });
    }
    // ── 未保存改动检测：与服务器最新数据对比，防止完成时丢失未保存修改 ──
    if (await checkUnsaved()) {
      message.warning("有未保存的修改，请先点击保存再完成");
      return;
    }
    try{await(casesApi as any).completeHybSeq(selectedBatch.id);message.success("已完成");setSelectedBatch(null);fetchBatches()}catch{message.error("失败")}};
  const deleteBatch = async(id:string)=>{try{await(casesApi as any).deleteHybSeqBatch(id);message.success("已删除");setSelectedBatch(null);fetchBatches()}catch(e:any){message.error(e?.response?.data?.detail||"删除失败")}};

  const batchColumns=[
    {title:"批次号",dataIndex:"batch_number",width:130,render:(v:string)=><Text code style={{fontSize:12}}>{v}</Text>},
    {title:"Chip号",dataIndex:"chip_number",width:66,render:(v:string)=>(v?<Text code style={{fontSize:12}}>{v}</Text>:<Text type="secondary" style={{fontSize:11}}>-</Text>)},
    {title:"状态",dataIndex:"status",width:60,render:(v:string)=>{const c:Record<string,string>={DRAFT:"default",IN_PROGRESS:"blue",COMPLETED:"green"},l:Record<string,string>={DRAFT:"待处理",IN_PROGRESS:"处理中",COMPLETED:"已完成"};return<Tag color={c[v]||"default"}>{l[v]||v}</Tag>}},
    {title:"样本",width:100,render:(_:any,r:BatchItem)=><Text style={{fontSize:11}}>👩{r.female_count} 👨{r.male_blood_count+r.male_other_count}</Text>},
  ];

  const th:React.CSSProperties={border:"1px solid #bbb",padding:"4px 8px",textAlign:"center",fontWeight:700,background:"#d5e8d4",fontSize:12};
  const td:React.CSSProperties={border:"1px solid #d9d9d9",padding:"4px 6px",textAlign:"center",fontSize:12};
  /** 建批次时填的 Chip 号（详情接口在 hyb_seq_data 里，列表接口在顶层） */
  const detailChip = String((selectedBatch as any)?.hyb_seq_data?.chip_number || (selectedBatch as any)?.chip_number || "");

  return (
    <div style={{display:"flex",height:"calc(100vh - 140px)",gap:12}}>
      <Card size="small" style={{width:sidebarCollapsed?50:440,flexShrink:0,transition:"width 0.25s",overflow:"hidden"}}
        title={sidebarCollapsed?undefined:"杂交及测序"}
        extra={<Button type="text" size="small" icon={sidebarCollapsed?<MenuUnfoldOutlined/>:<MenuFoldOutlined/>} onClick={()=>setSidebarCollapsed(!sidebarCollapsed)}/>}>
        {!sidebarCollapsed&&(<>
          <Button type="primary" icon={<PlusOutlined/>} block onClick={openNewBatch} style={{marginBottom:8}}>新建上机批次</Button>
          <Table dataSource={batches} rowKey="id" loading={loading} size="small" pagination={false} scroll={{y:"calc(100vh - 280px)"}}
            onRow={(r:BatchItem)=>({onClick:()=>switchBatch(r.id),style:{background:selectedBatch?.id===r.id?"#e6f4ff":undefined,cursor:"pointer"}})} columns={batchColumns}/>
        </>)}
      </Card>
      <div style={{flex:1,overflow:"auto"}}>
        {selectedBatch?(
          <ConfigProvider componentDisabled={selectedBatch.status === "COMPLETED"}>
          <Card size="small" title={<Space><Text strong>{selectedBatch.batch_number}</Text>{detailChip&&<Tag color="geekblue">Chip号 {detailChip}</Tag>}<Tag color={selectedBatch.status==="COMPLETED"?"green":selectedBatch.status==="IN_PROGRESS"?"blue":"default"}>{selectedBatch.status_display}</Tag>{selectedBatch.status==="COMPLETED"&&<Tag color="default">🔒 只读</Tag>}</Space>}
            extra={<Space>
              {<ConfigProvider componentDisabled={false}><Button size="small" danger icon={<DeleteOutlined/>} onClick={async()=>{ const r = await confirmBatchDelete("hybseq", selectedBatch.id, async () => { fetchBatches(); setSelectedBatch(null as any); }); if (r.ok) await deleteBatch(selectedBatch.id); }}>删除</Button></ConfigProvider>}
              <Button disabled={false} icon={<ReloadOutlined/>} size="small" loading={batchLoading} onClick={()=>fetchDetail(selectedBatch.id)}>刷新</Button>
              {selectedBatch.status!=="COMPLETED"&&<>
                <Button type="primary" icon={<CheckOutlined/>} size="small" loading={saving} onClick={save}>保存</Button>
                <Popconfirm title="完成批次？" onConfirm={completeBatch}><Button type="primary" size="small" danger>完成</Button></Popconfirm>
              </>}
            </Space>}>
            {/* Mix dilution table — ON TOP */}
            {(
              <Card size="small" title="🧪 Mix 稀释表" style={{marginBottom:12}}>
                <div style={{overflowX:"auto"}}>
                  <table style={{borderCollapse:"collapse",width:"100%",fontSize:12,tableLayout:"fixed"}}>
                    <thead><tr>
                      <th style={{...th,width:80}}>mix编号</th>
                      <th style={{...th,width:150}}>mix来源</th>
                      <th style={{...th,width:90}}>文库浓度</th>
                      <th style={{...th,width:65}}>投入量</th>
                      <th style={{...th,width:75}}>投入体积</th>
                      <th style={{...th,width:85}}>理论浓度</th>
                      <th style={{...th,width:65}}>预期浓度</th>
                      <th style={{...th,width:75}}>加水量</th>
                    </tr></thead>
                    <tbody>
                      {mixRows.map((r,i)=>(
                        <tr key={i} style={{background:"#e8f5e9"}}>
                          <td style={td}><Tag color="blue">{r.mix_name}</Tag>{isExtraRow(i) && <Tag color="purple" style={{marginInlineStart:4}}>新增</Tag>}</td>
                          <td style={{...td,overflow:"hidden"}}>{
                            isExtraRow(i)
                              ? <Input size="small" value={r.source} placeholder="填写来源/备注"
                                  onChange={(e)=>updateMixCell(i,"source",e.target.value)} style={{width:"100%"}}/>
                              : <Tooltip title={r.source||""}><div style={{overflow:"hidden",textOverflow:"ellipsis",whiteSpace:"nowrap"}}>{r.source||"-"}</div></Tooltip>
                          }</td>
                          <td style={td}><InputNumber id={`mix-conc-${i}`} size="small" min={0} step={0.001} value={r.library_conc}
                            onChange={v=>updateMixCell(i,"library_conc",v)}
                            onPressEnter={(e)=>{ e.preventDefault(); focusMixCell("conc", i+1); }}
                            style={{width:80}} placeholder="0"/></td>
                          <td style={td}><InputNumber id={`mix-amount-${i}`} size="small" min={0} step={0.1} value={r.input_amount}
                            onChange={v=>updateMixCell(i,"input_amount",v)}
                            onPressEnter={(e)=>{ e.preventDefault(); focusMixCell("amount", i+1); }}
                            style={{width:60}} placeholder="0"/></td>
                          <td style={{...td,fontFamily:"monospace"}}>{r.input_vol>0?r.input_vol.toFixed(2):"-"}</td>
                          {i===0?<td style={{...td,background:"#e6f7ff",fontWeight:700}} rowSpan={mixRows.length}>{mixSums.theoryConc.toFixed(2)}</td>:null}
                          <td style={td}><InputNumber id={`mix-expect-${i}`} size="small" min={0} step={0.1} value={r.expected_conc}
                            onChange={v=>updateMixCell(i,"expected_conc",v)}
                            onPressEnter={(e)=>{ e.preventDefault(); focusMixCell("expect", i+1); }}
                            style={{width:60}} placeholder="0"/></td>
                          <td style={{...td,fontFamily:"monospace"}}>{mixSums.water>0?mixSums.water.toFixed(2):"-"}</td>
                        </tr>
                      ))}
                      <tr style={{background:"#f5f5f5"}}>
                        <td style={td} colSpan={8}>
                          <Button size="small" type="dashed" onClick={()=>{
                            setMixRows(prev=>[...prev,{mix_name:`mix${prev.length+1}`,source:"",library_conc:null,input_amount:10,input_vol:0,expected_conc:0.8,water_added:0}]);
                          }} style={{width:"100%"}}>＋ 新增行（研发样本·来源可填）</Button>
                        </td>
                      </tr>
                      <tr style={{background:"#fffbe6",fontWeight:600}}>
                        <td style={td} colSpan={6}>最终检测浓度: <InputNumber size="small" min={0} step={0.001} value={finalConc} onChange={v=>v!==null&&setFinalConc(v)} style={{width:80}}/></td>
                        <td style={td} colSpan={2}>总投入: {mixSums.totalInput.toFixed(2)} ng | 总体积: {mixSums.totalVol.toFixed(2)} μL | 加水量按预期浓度 {mixSums.expectedConc ? mixSums.expectedConc : "-"}</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </Card>
            )}

            {/* Platform + Basic Info */}
            <Card size="small" style={{marginBottom:12}}>
              <Space direction="vertical" style={{width:"100%"}}>
                <Space wrap>
                  <Text strong>测序平台:</Text>
                  <Select style={{width:230}} value={platform||undefined} onChange={setPlatform} options={PLATFORM_OPTIONS} placeholder="选择测序平台"/>
                  <Text>Read Type:</Text>
                  <Select style={{width:100}} options={READ_TYPE_OPTIONS} value={readType||undefined} onChange={v=>{setReadType(v||"");form.setFieldsValue({read_type:v})}} placeholder="选择"/>
                </Space>
                <Form form={form} layout="inline" style={{flexWrap:"wrap",gap:8}}>
                  <Form.Item name="seq_date" label="日期"><DatePicker size="small" style={{width:120}}/></Form.Item>
                  <Form.Item name="seq_time" label="时间"><TimePicker size="small" format="HH:mm" style={{width:90}}/></Form.Item>
                  <Form.Item name="chip_number" label="Chip号"><Input size="small" style={{width:120}} placeholder="chip编号"/></Form.Item>
                </Form>
                {/* 2026-11-09：设备（金属浴 / PCR仪 / Qubit），整批一套，多个可多选 */}
                <Space wrap size={8}>
                  {SEQ_DEVICES.map(d => {
                    const cur = String(seqDev[d.key] || "").split("、").map(x => x.trim()).filter(Boolean);
                    return (
                      <span key={d.key} style={{ display: "inline-flex", alignItems: "center", gap: 4 }}>
                        <span style={{ color: "#666", fontSize: 12 }}>{d.label}:</span>
                        <Select size="small" mode="multiple" style={{ width: d.width || 220 }} maxTagCount={1} allowClear
                          placeholder="选择设备号（可多选）"
                          value={cur}
                          onChange={(v: string[]) => setSeqDev(p => ({ ...p, [d.key]: v.filter(Boolean).join("、") }))}
                          options={Array.from(new Set([...d.options, ...cur])).map(o => ({ label: o, value: o }))} />
                      </span>
                    );
                  })}
                </Space>
              </Space>
            </Card>

            {/* Reagents（2026-11-09 重写：试剂 | 名称（货号）| 批号 | 有效期，默认上一批） */}
            <Card size="small" title="🧪 试剂" style={{marginBottom:12}}>
              <table style={{borderCollapse:"collapse",width:"100%",fontSize:13}}>
                <thead><tr>
                  {["试剂","试剂盒名称（货号）","批号","有效期"].map((h,i)=>(
                    <th key={h} style={{border:"1px solid #ddd",padding:"6px 10px",background:"#f5f5f5",textAlign:i===0?"center":"left",width: i===0?110:(i===1?undefined:(i===2?180:150))}}>{h}</th>
                  ))}
                </tr></thead>
                <tbody>
                  {RG_CATS.map(cat=>{
                    const opts = rgOpts(cat.key);
                    const val = cat.key==="hyb" ? hybKit : cat.key==="seq" ? seqKit : cat.key==="quant" ? quantKitH : "";
                    const setVal = cat.key==="hyb" ? setHybKit : cat.key==="seq" ? setSeqKit : cat.key==="quant" ? setQuantKitH : null;
                    const fixed = !opts.length ? (FIXED_REAGENTS as any)[cat.key] : null;
                    const cell = {border:"1px solid #ddd",padding:"4px 8px",verticalAlign:"middle" as const};
                    return (
                      <tr key={cat.key}>
                        <td style={{...cell,textAlign:"center",fontWeight:600}}>{cat.name}</td>
                        <td style={cell}>
                          {opts.length? (
                            <Select size="small" style={{width:"100%"}} allowClear
                              value={val || undefined}
                              onChange={(v:any)=>{ if (cat.key==="hyb"||cat.key==="seq") onKitChange(cat.key, v); else setVal && setVal(v||""); }}
                              placeholder="选择试剂（名称 / 货号）"
                              options={opts.map(o=>({ value:o.value, label:`${o.label}（${o.cat}）` }))} />
                          ) : (
                            <span>{fixed.label}<Text code style={{marginLeft:6}}>{fixed.cat}</Text></span>
                          )}
                        </td>
                        <td style={cell}>
                          <Input size="small" placeholder="批号"
                            value={rgLots[cat.key]?.lot || ""}
                            onChange={e=>setRgLots(p=>({...p,[cat.key]:{...(p[cat.key]||{expiry:""}),lot:e.target.value}}))} />
                        </td>
                        <td style={cell}>
                          <DatePicker size="small" picker="month" placeholder="有效期" format="YYYY-MM" style={{width:"100%"}}
                            value={rgLots[cat.key]?.expiry?dayjs(rgLots[cat.key].expiry):null}
                            onChange={(d:any)=>setRgLots(p=>({...p,[cat.key]:{...(p[cat.key]||{lot:""}),expiry:d?d.format("YYYY-MM"):""}}))} />
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              <div style={{marginTop:6,fontSize:11,color:"#999"}}>
                批号 / 有效期按试剂记忆（杂交/测序按试剂盒各记一份）；新批次先选试剂盒，再自动带出该盒上次保存的批号 / 有效期；清空后保存，下次新建即为空。
              </div>
            </Card>

            {/* Step confirmations */}
            <Card size="small" style={{marginBottom:12}}>
              <Text strong style={{marginBottom:8,display:"block"}}>📋 步骤确认</Text>
              <Space wrap>{STEPS.map(s=><Checkbox key={s.key} checked={!!stepConfirmations[s.key]} onChange={e=>setStepConfirmations(p=>({...p,[s.key]:e.target.checked}))}>{s.label}</Checkbox>)}</Space>
            </Card>

            {/* Index table — NIPT-style */}
            {selectedBatch.female_samples&&selectedBatch.female_samples.length>0&&(
              <Card size="small" title={`📊 Index列表 — ${selectedBatch.sample_count} 样本`} style={{marginBottom:12}} extra={<Button size="small" icon={<DownloadOutlined/>} disabled={false} onClick={handleDownloadCsv}>下载CSV</Button>}>
                <div style={{overflowX:"auto"}}>
                  <table style={{borderCollapse:"collapse",width:"100%",fontSize:12,tableLayout:"fixed"}}>
                    <thead><tr>
                      <th style={{...th,width:36}}>#</th>
                      <th style={{...th,width:90}}>PT编号</th>
                      <th style={{...th,width:55}}>Index</th>
                      <th style={{...th,width:80}}>I7</th>
                      <th style={{...th,width:80}}>I5</th>
                      <th style={{...th,width:140}}>批次号</th>
                      <th style={{...th,width:140}}>上传ID</th>
                    </tr></thead>
                    <tbody>
                      {hybRows.map((s:any,i:number)=>{
                        const idxVal = s.index||String(i+1);
                        const idxNum = parseInt(idxVal)||0;
                        const padded = String(idxNum||"").padStart(3,"0");
                        const seq = INDEX_LOOKUP[padded] || {i7:"",i5:""};
                        const chip = selectedBatch.hyb_seq_data?.chip_number || selectedBatch.batch_number;
                        const ptId = s.test_sample_id||"-";
                        // 2026-11-18（用户口径）：上传ID 前面固定加 chip 前缀 → chip7055_002_PT72467W
                        const uploadId = "chip"+chip+"_"+padded+"_"+ptId;

  return (
                          <tr key={i} style={{background:i%2===0?"#e8f5e9":"#fafafa"}}>
                            <td style={td}>{i+1}</td>
                            <td style={td}><Text code style={{fontSize:11}}>{ptId}</Text></td>
                            <td style={td}>{idxVal}</td>
                            <td style={td}>{seq.i7}</td>
                            <td style={td}>{seq.i5}</td>
                            <td style={td}>{chip}</td>
                            <td style={td}><Text style={{fontSize:11}}>{uploadId}</Text></td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
                {/* Index 查重（2026-10-14）：只提醒不拦，允许保存与完成 */}
                <div style={{marginTop:10}}>
                  {hybIndexCheck.dups.size===0 ? (
                    <Alert type="success" showIcon
                      message={`没有重复 Index（共 ${hybIndexCheck.total} 个样本）`} />
                  ) : (
                    <Alert type="warning" showIcon
                      message={`Index 重复 ${hybIndexCheck.dups.size} 个 —— 同号样本的 i7/i5 完全相同，测序下机无法区分（仅提示，不影响保存与完成）`}
                      description={
                        <div style={{fontSize:12, lineHeight:1.9}}>
                          {Array.from(hybIndexCheck.dups.entries()).map(([k, v]) => (
                            <div key={k}>
                              <Text strong>{`Index ${k}`}</Text>
                              {`：第 ${v.map(x => x.no).join(" / ")} 行（样本 ${v.map(x => x.pt).join(" / ")}）`}
                            </div>
                          ))}
                          <div style={{marginTop:4}}>
                            <Text type="secondary">请核对上游 mix 的 index 分配；本提示不阻止「保存」与「完成」。</Text>
                          </div>
                        </div>
                      } />
                  )}
                  {hybIndexCheck.empty > 0 && (
                    <Alert type="warning" showIcon style={{marginTop:8}}
                      message={`有 ${hybIndexCheck.empty} 个样本未填 Index —— 上传ID 会退化成行号（如 chip7055_005_PTxxxx），请到上游「汇」模块补填`} />
                  )}
                </div>
              </Card>
            )}
            <div style={{ marginTop: 12, padding: 8, background: "#fafafa", borderRadius: 4, fontSize: 12 }}>
              <Text type="secondary">操作人: </Text>
              <Select size="small" mode="multiple" maxTagCount="responsive" placeholder="可选择多个"
                style={{ width: 190, minWidth: 190 }}
                value={operators[selectedBatch.id] || splitPersons((selectedBatch as any).operator_name)}
                onChange={(v: string[]) => setOperators(prev => ({...prev, [selectedBatch.id]: v}))} allowClear>
                {PERSONS.map(p => <Select.Option key={p} value={p}>{p}</Select.Option>)}
              </Select>
              <Text type="secondary" style={{ marginLeft: 16 }}>审核人: </Text>
              <Select size="small" mode="multiple" maxTagCount="responsive" placeholder="可选择多个"
                style={{ width: 190, minWidth: 190 }}
                value={reviewers[selectedBatch.id] || splitPersons((selectedBatch as any).reviewer)}
                onChange={(v: string[]) => setReviewers(prev => ({...prev, [selectedBatch.id]: v}))} allowClear>
                {PERSONS.map(p => <Select.Option key={p} value={p}>{p}</Select.Option>)}
              </Select>

              <Button size="small" type="primary" style={{ marginLeft: 16 }} loading={saving} onClick={save}>保存</Button>
            </div>
          </Card>
          </ConfigProvider>
        ):(
          <div style={{textAlign:"center",paddingTop:100,color:"#999"}}><Title level={5} type="secondary">选择批次查看详情</Title><Button type="primary" icon={<PlusOutlined/>} onClick={openNewBatch}>新建上机批次</Button></div>
        )}
      </div>
      <Modal title="新建杂交测序批次" open={modalOpen} onOk={createBatch} onCancel={()=>setModalOpen(false)} width={650}
        confirmLoading={creating} cancelButtonProps={{disabled:creating}}
        okText={creating ? "创建中…" : `创建批次 (${selectedMixIds.size}个mix)`}>
        <div style={{marginBottom:12,padding:"8px 12px",background:"#f6ffed",borderRadius:6}}>
          <Text strong>批次号：</Text><Text code style={{fontSize:16}}>{batchNumberPreview}</Text>
        </div>
        <div style={{marginBottom:8}}>
          {lastChipInfo&&<div style={{fontSize:12,color:"#8c8c8c",marginBottom:2}}>上批 {lastChipInfo.batch} 使用：{lastChipInfo.chip}</div>}
          <Text>Chip号：</Text>
          <Input size="small" style={{width:150}} value={chipNumber} onChange={e=>{setChipNumber(e.target.value);const n=new Date();setBatchNumberPreview(`${n.getFullYear()}${String(n.getMonth()+1).padStart(2,"0")}${String(n.getDate()).padStart(2,"0")}-SEQ-${e.target.value||"???"}`)}} placeholder="输入chip号"/>
        </div>
        <div style={{maxHeight:350,overflow:"auto"}}>
          {pendingMixes.map(m=>{
            const checked = selectedMixIds.has(m.id);

  return (
              <div key={m.id} style={{padding:"4px 8px",borderBottom:"1px solid #f0f0f0",display:"flex",alignItems:"center",gap:8}}>
                <Checkbox checked={checked} onChange={()=>{setSelectedMixIds(p=>{const n=new Set(p);checked?n.delete(m.id):n.add(m.id);return n})}}/>
                <Tag color="blue">{m.mix_name}</Tag>
                <Text type="secondary">女:{m.female} 男:{m.male} 数据量:{m.data_amount}</Text>
                {!!m.missing && (
                  // 2026-11-05：差额 = 计划进本 mix 但没进来的样本（质检失败/被剔除），
                  // 不再是「比均摊目标少」→ 原来手动分组会误报成失败样本
                  <Tag color="orange" style={{fontSize:11,margin:0}}>
                    {m.missing} 个样本未进入杂交（质检失败或已剔除）
                  </Tag>
                )}
              </div>
            );
          })}
        </div>
      </Modal>

    </div>
  );
}